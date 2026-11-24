"""fake_joint_states: la cabeza de Orion, falsa, para calibrar sin robot.

Publica /nao/joint_states (HeadYaw y HeadPitch) a `rate_hz` y obedece a
/nao/joint_trajectory como el naoqi_driver (primer punto, sin interpolar). La
pose también se cambia con `ros2 param set /fake_joint_states head_yaw 0.4`.
"""

import rclpy
from rclpy.node import Node
from rcl_interfaces.msg import SetParametersResult
from sensor_msgs.msg import JointState
from trajectory_msgs.msg import JointTrajectory


class FakeJointStates(Node):

    def __init__(self):
        super().__init__('fake_joint_states')
        self.declare_parameter('head_yaw', 0.0)
        self.declare_parameter('head_pitch', 0.0)
        self.declare_parameter('rate_hz', 20.0)
        self.pos = {'HeadYaw': float(self.get_parameter('head_yaw').value),
                    'HeadPitch': float(self.get_parameter('head_pitch').value)}
        self.add_on_set_parameters_callback(self._on_params)
        self.pub = self.create_publisher(JointState, '/nao/joint_states', 10)
        self.create_subscription(JointTrajectory, '/nao/joint_trajectory', self._on_traj, 10)
        self.create_timer(1.0 / float(self.get_parameter('rate_hz').value), self._publicar)

    def _on_params(self, params):
        for p in params:
            if p.name == 'head_yaw':
                self.pos['HeadYaw'] = float(p.value)
            elif p.name == 'head_pitch':
                self.pos['HeadPitch'] = float(p.value)
        return SetParametersResult(successful=True)

    def _on_traj(self, msg: JointTrajectory):
        if not msg.points or len(msg.points[0].positions) != len(msg.joint_names):
            return
        for j, v in zip(msg.joint_names, msg.points[0].positions):
            if j in self.pos:
                self.pos[j] = float(v)

    def _publicar(self):
        msg = JointState()
        msg.header.stamp = self.get_clock().now().to_msg()
        msg.name = list(self.pos)
        msg.position = list(self.pos.values())
        self.pub.publish(msg)


def main():
    rclpy.init()
    node = FakeJointStates()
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
