"""fake_renderer: renderer falso para trabajar sin el robot.

Se suscribe a /veoveo/plan, imprime las acciones, publica /veoveo/plan_progress
{plan_id, evento: "habla_inicio"} cuando empieza el primer `say` y /veoveo/plan_done
después de un tiempo estimado: palabras de cada `say` a `words_per_s`, más las
esperas (`wait`), los giros de cabeza (`look_at.t`) y un tiempo fijo por
`point_at`. Los planes se ejecutan en orden, uno a la vez, como el renderer real.

Parámetros:
- `speed`: multiplica el tiempo estimado (1.0 = tiempo real, 0.0 = inmediato).
- `words_per_s`: velocidad de habla estimada (2.5 por defecto).
"""

import json
import time
from collections import deque

import rclpy
from rclpy.node import Node
from std_msgs.msg import String

POINT_AT_S = 1.5
MIN_DELAY_S = 0.01


def estimate_s(actions: list, words_per_s: float) -> float:
    total = 0.0
    for a in actions:
        t = a.get('type')
        if t == 'say':
            total += len(str(a.get('text', '')).split()) / words_per_s
        elif t == 'wait':
            total += float(a.get('s', 0))
        elif t == 'look_at':
            total += float(a.get('t', 0))
        elif t == 'point_at':
            total += POINT_AT_S
    return total


def describe(a: dict) -> str:
    t = a.get('type')
    if t == 'say':
        return f'say "{a.get("text")}"'
    if t == 'look_at':
        return f'look_at yaw={a.get("yaw")} pitch={a.get("pitch")} t={a.get("t")}'
    if t == 'point_at':
        return f'point_at ({a.get("x")}, {a.get("y")}, {a.get("z")}) {a.get("effector")}'
    if t == 'set_leds':
        return f'set_leds {a.get("color")}'
    if t == 'wait':
        return f'wait {a.get("s")} s'
    return json.dumps(a, ensure_ascii=False)


class FakeRenderer(Node):

    def __init__(self):
        super().__init__('fake_renderer')
        self.declare_parameter('speed', 1.0)
        self.declare_parameter('words_per_s', 2.5)
        self.speed = float(self.get_parameter('speed').value)
        self.wps = float(self.get_parameter('words_per_s').value)
        self.pub_done = self.create_publisher(String, '/veoveo/plan_done', 10)
        self.pub_progress = self.create_publisher(String, '/veoveo/plan_progress', 10)
        self.habla = None       # (plan_id, instante en que empieza a hablar)
        self.create_subscription(String, '/veoveo/plan', self._on_plan, 10)
        self.cola = deque()
        self.en_curso = None    # (plan_id, t0, fin)
        self.create_timer(0.01, self._on_tick)

    def _on_plan(self, msg: String):
        try:
            plan = json.loads(msg.data)
            pid = plan['meta']['plan_id']
            actions = plan.get('actions') or []
        except (ValueError, KeyError, TypeError) as e:
            self.get_logger().warning(f'Plan inválido ({e}): {msg.data[:200]}')
            return
        self.cola.append((pid, plan.get('meta', {}).get('tipo'), actions))

    def _on_tick(self):
        ahora = time.monotonic()
        if self.habla and ahora >= self.habla[1]:
            self.pub_progress.publish(String(data=json.dumps(
                {'plan_id': self.habla[0], 'evento': 'habla_inicio'})))
            self.habla = None
        if self.en_curso and ahora >= self.en_curso[2]:
            pid, t0, _ = self.en_curso
            self.en_curso = None
            self.pub_done.publish(String(data=json.dumps(
                {'plan_id': pid, 'ok': True, 'ms': round((ahora - t0) * 1000)})))
        if self.en_curso is None and self.cola:
            pid, tipo, actions = self.cola.popleft()
            self.get_logger().info(f'[{pid}] {tipo or ""}')
            for a in actions:
                self.get_logger().info(f'    {describe(a)}')
            delay = max(MIN_DELAY_S, estimate_s(actions, self.wps) * self.speed)
            self.en_curso = (pid, ahora, ahora + delay)
            i = next((n for n, a in enumerate(actions) if a.get('type') == 'say'), None)
            if i is not None:
                antes = estimate_s(actions[:i], self.wps) * self.speed
                self.habla = (pid, ahora + antes)


def main(args=None):
    rclpy.init(args=args)
    node = FakeRenderer()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
