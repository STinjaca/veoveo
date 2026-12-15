"""Bringup de veoveo: el de SinfonIA, sin cambios, más el guardián del driver.

Incluye `naoqi_bringup2_sinfonIA/naoqi_full_bringup.launch.py` tal cual (los
argumentos que se le pasen a este launch llegan también al incluido) y agrega
`guardian_driver`, que relanza `naoqi_driver` cuando queda vivo y mudo tras un corte de
red (core/guardian_driver.py). El repo de SinfonIA no se edita.

Uso (lo hace `make bringup`):
  ros2 launch veoveo bringup.launch.py nao_ip:=<ip> driver_params_file:=<yaml> [guardian:=false]
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    sinfonia = os.path.join(get_package_share_directory('naoqi_bringup2_sinfonIA'),
                            'launch', 'naoqi_full_bringup.launch.py')
    return LaunchDescription([
        DeclareLaunchArgument('guardian', default_value='true',
                              description='relanzar naoqi_driver si queda mudo tras un corte'),
        DeclareLaunchArgument('config_dir', default_value='',
                              description='carpeta con renderer.yaml (vacío: la del paquete)'),
        DeclareLaunchArgument('robot_ns', default_value='/nao'),
        IncludeLaunchDescription(PythonLaunchDescriptionSource(sinfonia)),
        Node(package='veoveo', executable='guardian_driver', name='guardian_driver',
             output='screen', condition=IfCondition(LaunchConfiguration('guardian')),
             parameters=[{'config_dir': LaunchConfiguration('config_dir'),
                          'robot_ns': LaunchConfiguration('robot_ns')}]),
    ])
