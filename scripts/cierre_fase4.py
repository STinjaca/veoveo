#!/usr/bin/env python3
"""Prueba de cierre del juego sin robot: una sesión en modo llm y una en modo guion.

Corre dentro del contenedor aislado (`make cierre-fase4`), con el paquete ya
compilado. Para cada modo escribe un session.yaml temporal (el instalado, con
`modo`, `curso` y `sesion` propios), lanza `juego_sin_robot.launch.py`
(event_logger, game_manager, vision_node mock y fake_renderer inmediato), juega la
práctica y las 8 rondas, guarda /veoveo/events en JSONL y verifica los eventos.

Cada intento manda unmute, mute y la transcripción, como hará el mic_client. Las
fallas de red se simulan con parámetros de los nodos mock (servicio set_parameters):
`mock_llm_falla` y `mock_clue_falla` en el game_manager y `mock_falla` en el vision_node.

Sesión guion (desarrollo sin red; el guion inteligente genera todas las frases):
    0: práctica → acierto en la pista 1
    1: ambiguo (el mismo puesto repite); fallo con un objeto del mismo color
       (plantilla), fallo sin objeto (frase fija) y acierto
    2: juez LLM caído → acierto en la pista 3; decide el juez determinista
    3: 9 fallos; los tres primeros nombran objetos y la pista 2 sale de la regla
    4: 30 s sin unmute y, con el juez lento, acierto sin bloquear el nodo
    5: 3 fallos y acierto en la pista 2
    6: rendición
    7: visión caída → elección por calibración; saltar ronda
    8: pausa, corrección de transcripción y corrección de veredicto a acierto
Sesión llm (el sistema del estudio):
    0: práctica → pista 1 del LLM y acierto
    1: pista 1 filtrada (nombra un objeto); 3 fallos, pista 2 del LLM con los
       intentos fallidos y acierto en la pista 2
    2: ClueLLM caído → pista 2 de la regla, degradada; rendición
    3: pista 2 del LLM filtrada (letra inicial) → regla; acierto en la pista 2
    4: visión caída → calibración y pista 1 de la ficha; saltar ronda
    5: pausa, veto de la pista 1, corrección de transcripción y de veredicto
    6: 9 fallos
    7: juez LLM caído → acierto en la pista 3
    8: ambiguo y acierto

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
from veoveo.core.guion import GuionInteligente
from veoveo.core.text import lema

QOS_STATE = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL)
FALLO = 'no sé qué es'          # el juez no lo reconoce y el LLM mock devuelve null
AMBIGUO = 'el banano o la manzana'   # nombra dos objetos: el LLM mock lo marca ambiguo
COMUNES = ('ts', 'sesion', 'curso', 'ronda', 'modo', 'estado', 'tipo')
MODOS = ('llm', 'guion')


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

    def iniciar(self, timeout: float = 30.0):
        """Inicia la sesión con {cmd: start}, como el operador, cuando el game_manager
        escucha /veoveo/control y el arnés y el event_logger están suscritos a
        /veoveo/events (así no se pierde ningún evento del arranque)."""
        self.spin_until(lambda: (self.pub_ctrl.get_subscription_count() >= 1
                                 and self.count_subscribers('/veoveo/events') >= 2
                                 and self.count_publishers('/veoveo/events') >= 1
                                 and self.state.get('estado') == 'inicio'),
                        timeout, 'el game_manager listo para iniciar')
        self.spin_for(0.5)
        self.control('start')

    def ronda_lista(self, timeout: float = 15.0):
        """Espera el primer turno de la ronda sin consumirlo (para leer el objeto)."""
        n = self._turnos_usados
        self.spin_until(lambda: len(self.turns) > n, timeout, 'el primer turno de la ronda')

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

    def intentar(self, turno: dict, texto: str, stt_s: float = 0.0):
        """`stt_s`: espera entre el mute y la transcripción, como la de Whisper."""
        t = time.time()
        self._pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'unmute'})
        self.spin_for(0.05)
        pensando = self._pensando()
        self._pub(self.pub_mic, {'turn_id': turno['turn_id'], 'evento': 'mute'})
        # Como el mic_client real, que transcribe después del mute: la transcripción
        # sale cuando el robot ya empezó a "pensar".
        self.spin_until(lambda: self._pensando() > pensando, 5, 'la frase de pensando')
        if stt_s:
            self.spin_for(stt_s)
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

    def otros(self, n: int) -> list:
        """`n` objetos de juego distintos del elegido; el primero comparte su color."""
        elegido = self.catalog.get(self.state['objeto'])
        resto = [o for o in self.catalog.juego if o.id != elegido.id]
        resto.sort(key=lambda o: lema(o.color) != lema(elegido.color))   # estable
        return [f'es {o.nombre}' for o in resto[:n]]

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
def jugar_guion(h: Harness):
    gm, vn = '/game_manager', '/vision_node'
    # 0 · práctica: acierto en la pista 1
    t = h.turno(timeout=30)
    h.intentar(t, h.respuesta()); h.retirar()
    # 1 · ambiguo; fallo con un objeto del mismo color (plantilla), fallo sin objeto y acierto
    t = h.turno()
    h.intentar(t, AMBIGUO)
    t2 = h.turno()
    assert t2['seat'] == t['seat'], 'tras un ambiguo debe repetir el mismo puesto'
    h.intentar(t2, h.otros(1)[0])
    h.intentar(h.turno(), FALLO)
    h.intentar(h.turno(), h.respuesta())
    h.retirar(antes=lambda: h.param(gm, 'mock_llm_falla', 'error'))
    # 2 · juez LLM caído; acierto en la pista 3
    h.fallar_y_seguir(6)
    h.intentar(h.turno(), h.respuesta())
    h.retirar(antes=lambda: h.param(gm, 'mock_llm_falla', 'no'))
    # 3 · 9 fallos; los tres primeros nombran objetos (pista 2 por regla)
    h.ronda_lista()
    for texto in h.otros(3):
        h.intentar(h.turno(), texto)
    h.fallar_y_seguir(6)
    h.retirar()
    # 4 · 30 s sin unmute y, con el juez lento, acierto sin bloquear el nodo. El intento
    # nombra dos objetos para que vaya al LLM; al vencer, el respaldo toma el último. Sin
    # negaciones: con una, el respaldo daría fallo para revisión.
    h.turno()
    print('   ronda 4: esperando el timeout de 30 s sin unmute...', flush=True)
    t = h.turno(timeout=40)
    h.param(gm, 'mock_llm_falla', 'lento')
    n0, t0 = len(h.state_t), time.monotonic()
    # Con 0,5 s de Whisper, el juez lento vence a 2,5 s del mute: la muletilla (2 s) sale antes.
    h.intentar(t, f'{h.otros(1)[0]} o {h.respuesta()}', stt_s=0.5)
    h.evento(lambda e: (e['tipo'] == 'veredicto' and e['ronda'] == 4
                        and e['resultado'] == 'acierto'), 15, 'el veredicto lento de la ronda 4')
    h.lento = {'s': time.monotonic() - t0,
               'estados': sum(1 for x in h.state_t[n0:] if x - t0 < 1.9)}
    h.param(gm, 'mock_llm_falla', 'no')
    h.retirar()
    # 5 · 3 fallos y acierto en la pista 2
    h.fallar_y_seguir(3)
    h.intentar(h.turno(), h.respuesta())
    h.retirar()
    # 6 · rendición
    h.intentar(h.turno(), '¡Nos rendimos!')
    h.retirar(antes=lambda: h.param(vn, 'mock_falla', 'error'))
    # 7 · visión caída; elección por calibración y saltar ronda
    h.turno()
    h.control('skip')
    h.retirar(antes=lambda: h.param(vn, 'mock_falla', 'no'))
    # 8 · pausa, corrección de transcripción y de veredicto
    corregir(h, vetar=False)
    h.evento(lambda e: e['tipo'] == 'fin_sesion', 15, 'fin_sesion')


def jugar_llm(h: Harness):
    gm, vn = '/game_manager', '/vision_node'
    # 0 · práctica: pista 1 del LLM y acierto
    t = h.turno(timeout=30)
    h.intentar(t, h.respuesta())
    h.retirar(antes=lambda: h.param(vn, 'mock_falla', 'pista_con_nombre'))
    # 1 · pista 1 filtrada; 3 fallos con objetos, pista 2 del LLM y acierto
    h.ronda_lista()
    for texto in h.otros(3):
        h.intentar(h.turno(), texto)
    h.intentar(h.turno(), h.respuesta())
    h.retirar(antes=lambda: (h.param(vn, 'mock_falla', 'no'),
                             h.param(gm, 'mock_clue_falla', 'error')))
    # 2 · ClueLLM caído; pista 2 de la regla y rendición
    h.fallar_y_seguir(3)
    h.intentar(h.turno(), '¡Nos rendimos!')
    h.retirar(antes=lambda: h.param(gm, 'mock_clue_falla', 'pista_con_letra'))
    # 3 · pista 2 del LLM filtrada (letra inicial) → regla; acierto en la pista 2
    h.fallar_y_seguir(3)
    h.intentar(h.turno(), h.respuesta())
    h.retirar(antes=lambda: (h.param(gm, 'mock_clue_falla', 'no'),
                             h.param(vn, 'mock_falla', 'error')))
    # 4 · visión caída; calibración y saltar ronda
    h.turno()
    h.control('skip')
    h.retirar(antes=lambda: h.param(vn, 'mock_falla', 'no'))
    # 5 · pausa, veto de la pista 1, corrección de transcripción y de veredicto
    corregir(h, vetar=True)
    # 6 · 9 fallos
    h.fallar_y_seguir(9)
    h.retirar(antes=lambda: h.param(gm, 'mock_llm_falla', 'error'))
    # 7 · juez LLM caído; acierto en la pista 3
    h.fallar_y_seguir(6)
    h.intentar(h.turno(), h.respuesta())
    h.retirar(antes=lambda: h.param(gm, 'mock_llm_falla', 'no'))
    # 8 · ambiguo y acierto
    t = h.turno()
    h.intentar(t, AMBIGUO)
    h.intentar(h.turno(), h.respuesta())
    h.retirar()
    h.evento(lambda e: e['tipo'] == 'fin_sesion', 15, 'fin_sesion')
# [/lp]


def corregir(h: Harness, vetar: bool):
    """Pausa y reanuda, veta la pista 1 (modo llm), falla, corrige la transcripción (sigue
    siendo fallo), falla de nuevo y el operador corrige el veredicto a acierto."""
    t = h.turno()
    ronda = h.state.get('ronda')
    h.control('pause')
    h.spin_for(1.0)
    h.control('resume')
    if vetar:
        h.control('veto_clue', k=1)
    h.intentar(t, FALLO)
    h.evento(lambda e: e['tipo'] == 'veredicto' and e['ronda'] == ronda, 10,
             f'el veredicto de la ronda {ronda}')
    h.control('fix_transcript', texto='no sé, ¿un trapo?')    # sigue siendo fallo
    t = h.turno()
    h.intentar(t, 'la tapa')
    h.evento(lambda e: e['tipo'] == 'intento' and e.get('turn_id') == t['turn_id'], 10,
             f'el segundo intento de la ronda {ronda}')
    h.evento(lambda e: e['tipo'] == 'veredicto' and e['ronda'] == ronda
             and sum(1 for x in h.events if x['tipo'] == 'veredicto' and x['ronda'] == ronda) >= 3,
             10, f'el segundo veredicto de la ronda {ronda}')
    h.control('fix_verdict', resultado='acierto')
    h.retirar()


JUGAR = {'guion': jugar_guion, 'llm': jugar_llm}

# Revelar por ronda: (motivo, acierto, pistas, intentos). El ambiguo no cuenta.
REVELAR = {
    'guion': {0: ('acierto', True, 1, 1), 1: ('acierto', True, 1, 3), 2: ('acierto', True, 3, 7),
          3: ('9_fallos', False, 3, 9), 4: ('acierto', True, 1, 2), 5: ('acierto', True, 2, 4),
          6: ('rendicion', False, 1, 1), 8: ('acierto', True, 1, 2)},
    'llm': {0: ('acierto', True, 1, 1), 1: ('acierto', True, 2, 4), 2: ('rendicion', False, 2, 4),
          3: ('acierto', True, 2, 4), 5: ('acierto', True, 1, 2), 6: ('9_fallos', False, 3, 9),
          7: ('acierto', True, 3, 7), 8: ('acierto', True, 1, 1)},
}
SALTADA = {'guion': 7, 'llm': 4}
DEGRADADAS = {'guion': [2, 4, 7], 'llm': [2, 4, 7]}
JUEZ_CAIDO = {'guion': 2, 'llm': 7}
CORREGIDA = {'guion': 8, 'llm': 5}


def verificar(events: list, session: dict, catalog=None) -> list:
    """Devuelve la lista de fallos (vacía si todo está bien)."""
    fallos = []
    cond = session['modo']
    sin_registro = session.get('sin_registro', [])

    def check(c, msg):
        if not c:
            fallos.append(f'[{cond}] {msg}')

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

    # Un solo modo y un curso en toda la sesión; la práctica marcada.
    check({(e.get('modo'), e.get('curso')) for e in events} == {(cond, session['curso'])},
          'modo o curso distintos de session.yaml')
    check(not any('condicion' in e or 'bloque' in e for e in events), 'evento con condicion o bloque')
    check(all(e.get('practica') is True for e in por_ronda[0])
          and not any('practica' in e for r in range(1, 9) for e in por_ronda[r]),
          'práctica mal marcada')
    for r in range(9):
        check(len(de(r, 'barrido_zona')) == 3, f'ronda {r}: barrido_zona != 3')
        check(len(de(r, 'eleccion')) == 1, f'ronda {r}: eleccion != 1')
        check(len(de(r, 'control', cmd='retirado')) == 1, f'ronda {r}: control retirado != 1')

    # Muletilla: solo cuando el juicio tarda (ronda 4 del modo guion, juez lento).
    mul = [e['ronda'] for e in events if e['tipo'] == 'muletilla']
    check(mul == ([4] if cond == 'guion' else []), f'muletillas en rondas {mul}')

    # Postura y temperatura: una lectura de las piernas por ronda (fuente mock).
    for r in range(9):
        temp = de(r, 'temperatura')
        check(len(temp) == 1 and temp[0]['fuente'] == 'mock' and temp[0]['max_c'] is not None,
              f'ronda {r}: temperatura {temp}')

    pre = [e for e in events if e['tipo'] == 'preflight']
    check(len(pre) == 1 and pre[0]['resultado'] == 'omitido' and pre[0]['provider'] == 'mock',
          f'preflight != 1 omitido: {pre}')
    check(pre and all(set(pre[0].get(k) or {}) == {'ok', 'detalle'}
                      for k in ('juez_llm', 'pista2', 'vision')),
          f'preflight sin un resultado por servicio: {pre}')

    # Juez híbrido: un intento con un solo candidato lo decide la comparación local
    # (via local, sin juez_llm); los demás pasan por el LLM (un juez_llm por cada uno,
    # incluida la re-evaluación de una transcripción), aunque falle y decida el respaldo.
    for r in range(9):
        juzgados = [e for e in de(r, 'veredicto') if e['metodo'] not in ('comando', 'timeout', 'operador')]
        check(all(e.get('via') in ('local', 'llm') for e in juzgados), f'ronda {r}: veredicto sin via')
        al_llm = [e for e in juzgados if e['via'] == 'llm' or e['degradado']]
        check(len(de(r, 'juez_llm')) == len(al_llm), f'ronda {r}: juez_llm != intentos que fueron al LLM')
    locales = [e for e in events if e['tipo'] == 'veredicto' and e.get('via') == 'local'
               and not e['degradado'] and not e['revision']]
    check(locales and all(e['metodo'] in ('exacto', 'similitud') for e in locales),
          'ningún veredicto decidido por la comparación local')

    for r, exp in REVELAR[cond].items():
        rev = de(r, 'revelar')
        got = (rev[0]['motivo'], rev[0]['acierto'], rev[0]['pistas'], rev[0]['intentos']) if len(rev) == 1 else rev
        check(got == exp, f'ronda {r}: revelar {got} != {exp}')
    sal = SALTADA[cond]
    check(len(de(sal, 'ronda_saltada')) == 1 and not de(sal, 'revelar'), f'ronda {sal}: no quedó como saltada')

    # Pistas: la 1 y la 3 de la ficha (guion) o la 1 del LLM (llm); la 2 por regla o del LLM.
    pistas = {r: {e['k']: e for e in de(r, 'pista_generada')} for r in range(9)}
    reacciones = [e for e in events if e['tipo'] == 'reaccion']
    for r in range(9):
        if 3 in pistas[r]:
            check(pistas[r][3]['fuente'] == 'ficha', f'ronda {r}: pista 3 no es de la ficha')
    if cond == 'guion':
        for r in range(9):
            check(pistas[r].get(1, {}).get('fuente') == 'ficha', f'ronda {r}: pista 1 no es de la ficha')
            check(pistas[r].get(2, {}).get('fuente', 'regla') == 'regla', f'ronda {r}: pista 2 no es regla')
        check({e['fuente'] for e in reacciones} <= {'guion', 'regla'}, 'reacción que no es del guion')
        f1 = [e for e in de(1, 'reaccion') if e['momento'] == 'fallo']
        check([(e['fuente'], e.get('atributo')) for e in f1] == [('regla', 'color'), ('guion', None)],
              f'ronda 1: reacciones a los fallos {f1}')
        # Ronda 3: la pista 2 es la que calcula el guion con lo que se dijo.
        dichos = [e['objeto'] for e in de(3, 'veredicto', resultado='fallo') if e['objeto']][:3]
        elegido = de(3, 'eleccion')[0]['objeto']
        esperada = GuionInteligente(catalog).pista2(elegido, dichos)
        p2 = pistas[3].get(2, {})
        check((p2.get('texto'), p2.get('atributo'), p2.get('descartados')) ==
              (esperada.valor, esperada.tipo, esperada.descartados),
              f'ronda 3: pista 2 {p2} != regla {esperada} (dichos {dichos})')
        check(len(dichos) >= 2, f'ronda 3: pocos objetos dichos con registro: {dichos}')
    else:
        check(not {e['fuente'] for e in reacciones} & {'guion', 'regla'}, 'frase de guion en modo llm')
        check(any(e['fuente'] == 'llm' and e['momento'] in ('fallo', 'acierto') for e in reacciones),
              'sin reacciones del LLM')
        check(pistas[0].get(1, {}).get('fuente') == 'llm', f'práctica: pista 1 {pistas[0].get(1)}')
        # Ronda 1: pista 1 filtrada y pista 2 del LLM con los intentos fallidos.
        p1, p2 = pistas[1].get(1, {}), pistas[1].get(2, {})
        check(p1.get('fuente') == 'ficha' and p1.get('filtrada'), f'ronda 1: pista 1 {p1}')
        fallidos = [e['texto'] for e in de(1, 'intento') if e['texto'] is not None][:3]
        check(p2.get('fuente') == 'llm' and p2.get('intentos_previos') == fallidos
              and p2.get('ms') is not None, f'ronda 1: pista 2 {p2} (fallidos {fallidos})')
        check([e['k'] for e in de(1, 'pista_dicha')] == [1, 2], 'ronda 1: pistas dichas != 1, 2')
        # Ronda 2: ClueLLM caído → regla, degradada, con alerta.
        p2 = pistas[2].get(2, {})
        check(p2.get('fuente') == 'regla' and p2.get('degradado') and p2.get('error'), f'ronda 2: pista 2 {p2}')
        check(any('pista 2' in e['mensaje'] for e in de(2, 'alerta')), 'ronda 2: sin alerta de pista 2')
        # Ronda 3: pista 2 filtrada → regla, sin degradar.
        p2 = pistas[3].get(2, {})
        check(p2.get('fuente') == 'regla' and p2.get('filtrada') and not p2.get('degradado')
              and p2.get('texto', '').startswith('Empieza con la letra'), f'ronda 3: pista 2 {p2}')
        check(len(de(5, 'pista_vetada', k=1)) == 1, 'ronda 5: falta pista_vetada')
        check(pistas[4].get(1, {}).get('fuente') == 'ficha', 'ronda 4: pista 1 sin visión no es de la ficha')

    # Juez LLM caído → determinista, degradado, revisión y alerta.
    jc = JUEZ_CAIDO[cond]
    jl = de(jc, 'juez_llm')
    check(jl and all(e['degradado'] and e['error'] for e in jl), f'ronda {jc}: juez_llm no degradado')
    deg = [e for e in de(jc, 'veredicto') if e['degradado']]
    check(deg and all(e['revision'] and e['via'] == 'local' for e in deg),
          f'ronda {jc}: veredictos del respaldo {deg}')
    # Un determinista sin degradar solo puede ser de un puesto sin registro (para revisión).
    check(all(e['degradado'] or e['revision'] for e in de(jc, 'veredicto', metodo='determinista')),
          f'ronda {jc}: veredicto determinista sin degradar ni revisión')
    check(all(not e['degradado'] for e in de(jc, 'veredicto', resultado='acierto')),
          f'ronda {jc}: el acierto con un solo candidato no debía depender del LLM')
    check(len([e for e in de(jc, 'alerta') if 'juez LLM' in e['mensaje']]) == 1, f'ronda {jc}: alerta LLM != 1')
    check(not any(e['degradado'] for e in de(jc + 1, 'juez_llm')), f'ronda {jc + 1}: el LLM no se recuperó')

    # Ambiguo: el mismo puesto repite sin gastar intento.
    amb = 1 if cond == 'guion' else 8
    check(len(de(amb, 'veredicto', resultado='ambiguo', metodo='llm')) == 1, f'ronda {amb}: sin ambiguo')
    seats = [e['seat'] for e in de(amb, 'turno')]
    check(len(seats) >= 2 and seats[0] == seats[1], f'ronda {amb}: el puesto no repitió {seats}')

    if cond == 'guion':
        check(len(de(4, 'veredicto', resultado='fallo', metodo='timeout')) == 1, 'ronda 4: sin veredicto timeout')
        mul = de(4, 'muletilla')
        check(len(mul) == 1 and mul[0]['ms'] >= 2000, f'ronda 4: muletilla del juicio lento {mul}')
        lento = [e for e in de(4, 'juez_llm') if e['degradado']]
        check(len(lento) == 1 and 'sin respuesta' in (lento[0]['error'] or ''), f'ronda 4: juicio lento {lento}')

    # Visión caída → calibración.
    sal_ev = de(sal, 'eleccion')
    check(all(e['degradado'] for e in de(sal, 'barrido_zona')), f'ronda {sal}: barrido no degradado')
    check(sal_ev and sal_ev[0]['metodo'] == 'calibracion' and sal_ev[0]['degradado'], f'ronda {sal}: elección {sal_ev}')
    check(any('visión' in e['mensaje'] for e in de(sal, 'alerta')), f'ronda {sal}: sin alerta de visión')
    check(not any(e['degradado'] for e in de(sal + 1, 'barrido_zona')), f'ronda {sal + 1}: la visión no se recuperó')

    # Pausa y correcciones.
    c = CORREGIDA[cond]
    check(len(de(c, 'control', cmd='pause')) == 1 and len(de(c, 'control', cmd='resume')) == 1,
          f'ronda {c}: faltan pause/resume')
    corr = de(c, 'transcripcion_corregida')
    check(len(corr) == 1 and corr[0]['despues'] == 'no sé, ¿un trapo?', f'ronda {c}: falta transcripcion_corregida')
    check(len(de(c, 'veredicto', resultado='acierto', metodo='operador')) == 1, f'ronda {c}: falta corrección del operador')

    marcadas = sorted(e['ronda'] for e in events if e['tipo'] in ('revelar', 'ronda_saltada')
                      and e.get('degradada'))
    check(marcadas == DEGRADADAS[cond], f'rondas degradadas {marcadas} != {DEGRADADAS[cond]}')

    # Latencia y "pensando": una por cada intento que llegó con mute.
    con_mute = [e for e in events if e['tipo'] == 'intento' and not e.get('sin_unmute')]
    lat = [e for e in events if e['tipo'] == 'latencia']
    check(len(lat) == len(con_mute), f'latencia {len(lat)} != intentos con mute {len(con_mute)}')
    check({e['turn_id'] for e in lat} == {e['turn_id'] for e in con_mute}, 'latencia de turnos equivocados')
    check(all(0 <= e['ms_mute_a_voz'] <= e['ms_mute_a_respuesta'] for e in lat), 'latencias incoherentes')
    pensando = sum(1 for e in reacciones if e['momento'] == 'pensando')
    check(pensando == len(con_mute), f'frases de "pensando" {pensando} != intentos con mute {len(con_mute)}')

    objetos = [de(r, 'eleccion')[0]['objeto'] for r in range(1, 9) if de(r, 'eleccion')]
    check(len(set(objetos)) == len(objetos), f'objetos repetidos entre rondas: {objetos}')
    alertas = [e for e in events if e['tipo'] == 'alerta']
    check(not [a for a in alertas if 'reserva' in a['mensaje']], 'se usó la reserva')
    cal = [a for a in alertas if 'calibrado' in a['mensaje']]
    check(len(cal) == 1 and cal[0]['ronda'] == 0, f'alerta de calibración != 1 al iniciar: {cal}')
    check(len([e for e in events if e['tipo'] == 'fin_sesion']) == 1, 'fin_sesion != 1')

    # Privacidad: los puestos sin registro no dejan lo que dijeron.
    for e in events:
        if e['tipo'] == 'intento' and e.get('seat') in sin_registro:
            check(e.get('texto') is None and e.get('sin_registro'), f'puesto {e["seat"]} guardó texto')
        if e['tipo'] == 'reaccion' and e.get('sin_registro'):
            check(e.get('texto') is None, f'reacción de un puesto sin registro con texto: {e}')
    check(any(e['tipo'] == 'intento' and e.get('seat') in sin_registro for e in events),
          'ningún intento de un puesto sin registro (no se probó)')
    return fallos


def session_de_prueba(cfg: Path, modo: str, destino: Path) -> dict:
    """session.yaml instalado, con el modo, el curso y el nombre de sesión de la prueba."""
    import yaml
    with open(cfg / 'session.yaml', encoding='utf-8') as f:
        session = yaml.safe_load(f)
    session.update(modo=modo, curso=f'C{modo}', sesion=f'cierre-{modo}')
    destino.write_text(yaml.safe_dump(session, allow_unicode=True), encoding='utf-8')
    return session


def correr_sesion(out: Path, seed: int, logs_dir: str, modo: str, al_retirar=None):
    """Lanza el juego sin robot, juega la sesión en `modo` y devuelve
    (eventos, fallos, segundos, session).

    `logs_dir` es el directorio del event_logger: debe ser uno nuevo por corrida,
    para no mezclar pruebas con los logs de sesiones reales."""
    cfg = Path(get_package_share_directory('veoveo')) / 'config'
    catalog = load_catalog(cfg / 'catalog.yaml')
    session_file = Path(logs_dir) / f'session-{modo}.yaml'
    session = session_de_prueba(cfg, modo, session_file)

    if not rclpy.ok():
        rclpy.init()
    h = Harness(out, catalog)
    h.al_retirar = al_retirar
    launch_log = open(out.with_suffix('.launch.log'), 'w')
    proc = subprocess.Popen(
        ['ros2', 'launch', 'veoveo', 'juego_sin_robot.launch.py', 'speed:=0.0',
         f'seed:={seed}', f'logs_dir:={logs_dir}',
         f'session_file:={session_file}'],
        # Siempre el ejemplo del repo, aunque esta máquina tenga calibration.local.yaml:
        # la prueba espera su alerta de calibrado: false.
        env={**os.environ, 'VEOVEO_CALIBRATION': str(cfg / 'calibration.yaml')},
        stdout=launch_log, stderr=subprocess.STDOUT, start_new_session=True)
    t0 = time.monotonic()
    fallos = []
    try:
        h.iniciar()
        JUGAR[modo](h)
        if modo == 'guion':
            lento = getattr(h, 'lento', None)
            # El juez lento tarda ~llm_timeout_s (2 s); mientras tanto el estado debe seguir
            # publicándose (cada 1 s): si el juicio bloqueara el nodo, no llegaría ninguno.
            if not lento or lento['s'] < 1.8 or lento['estados'] < 1:
                fallos.append(f'[guion] ronda 4: el juicio lento bloqueó el nodo o no tardó: {lento}')
            else:
                print(f"   juicio lento: {lento['s']:.1f} s, {lento['estados']} estados publicados mientras tanto")
    except AssertionError as e:
        fallos.append(f'[{modo}] el guion de la prueba se detuvo: {e}')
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
    fallos += verificar(events, session, catalog)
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
    ap = argparse.ArgumentParser(description='Prueba de cierre: sesiones llm y guion sin robot')
    ap.add_argument('--out-dir', default='logs')
    ap.add_argument('--seed', type=int, default=4)
    ap.add_argument('--modos', nargs='+', default=list(MODOS), choices=MODOS)
    args = ap.parse_args()
    fallos = []
    for cond in args.modos:
        out = Path(args.out_dir) / f'cierre-fase4-{cond}.jsonl'
        out.parent.mkdir(parents=True, exist_ok=True)
        logs_dir = tempfile.mkdtemp(prefix=f'veoveo-cierre4-{cond}-')
        print(f'== Sesión {cond}', flush=True)
        events, f_, dur, _ = correr_sesion(out, args.seed, logs_dir, cond)
        print(f'{resumen(events, out)}\n({dur:.1f} s)', flush=True)
        fallos += f_
    if fallos:
        print('\nFALLÓ:')
        for f_ in fallos:
            print(f'  - {f_}')
        return 1
    print('\nOK: prueba de cierre superada (sesiones ' + ' y '.join(args.modos) + ').')
    rclpy.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
