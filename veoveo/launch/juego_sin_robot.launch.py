"""Juego completo sin robot: event_logger + game_manager + vision_node (mock) + fake_renderer.

    ros2 launch veoveo juego_sin_robot.launch.py speed:=1.0 seed:=-1

La sesión se inicia con {cmd: start} en /veoveo/control (o autostart:=true en pruebas):
    ros2 topic pub --once /veoveo/control std_msgs/msg/String "{data: '{\"cmd\": \"start\"}'}"

Con bridge:=true también arranca rosbridge (puerto 9090 en el contenedor) para la consola
y el mic_client: `make juego-consola` lo publica en el Mac.
"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import AnyLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    config_dir = LaunchConfiguration('config_dir')
    session_file = LaunchConfiguration('session_file')
    common = {'config_dir': config_dir, 'session_file': session_file}
    return LaunchDescription([
        DeclareLaunchArgument('config_dir', default_value='',
                              description='Directorio de config (vacío = share/veoveo/config)'),
        DeclareLaunchArgument('session_file', default_value='session.yaml'),
        DeclareLaunchArgument('speed', default_value='1.0',
                              description='fake_renderer: 1.0 tiempo real, 0.0 inmediato'),
        DeclareLaunchArgument('seed', default_value='-1', description='-1 = elección al azar'),
        DeclareLaunchArgument('autostart', default_value='false',
                              description='Solo para pruebas; en sesión se inicia con {cmd: start}'),
        DeclareLaunchArgument('autostart_delay_s', default_value='1.0'),
        DeclareLaunchArgument('logs_dir', default_value='',
                              description='Vacío = $VEOVEO_LOGS_DIR o logs/'),
        DeclareLaunchArgument('bridge', default_value='false',
                              description='true = también rosbridge (consola y mic_client)'),
        IncludeLaunchDescription(
            AnyLaunchDescriptionSource(PathJoinSubstitution(
                [FindPackageShare('rosbridge_server'), 'launch',
                 'rosbridge_websocket_launch.xml'])),
            condition=IfCondition(LaunchConfiguration('bridge'))),
        Node(package='veoveo', executable='event_logger', name='event_logger', output='screen',
             parameters=[{'logs_dir': LaunchConfiguration('logs_dir')}]),
        Node(package='veoveo', executable='vision_node', name='vision_node', output='screen',
             parameters=[common]),
        Node(package='veoveo', executable='fake_renderer', name='fake_renderer', output='screen',
             parameters=[{'speed': ParameterValue(LaunchConfiguration('speed'), value_type=float)}]),
        Node(package='veoveo', executable='game_manager', name='game_manager', output='screen',
             parameters=[{**common,
                          'seed': ParameterValue(LaunchConfiguration('seed'), value_type=int),
                          'autostart': ParameterValue(LaunchConfiguration('autostart'),
                                                      value_type=bool),
                          'autostart_delay_s': ParameterValue(
                              LaunchConfiguration('autostart_delay_s'), value_type=float)}]),
    ])
