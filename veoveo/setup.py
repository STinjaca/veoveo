from glob import glob

from setuptools import find_packages, setup

package_name = 'veoveo'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
        ('share/' + package_name + '/config/prompts', glob('config/prompts/*.yaml')),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
    ],
    install_requires=['setuptools', 'pyyaml'],
    zip_safe=True,
    maintainer='Santiago',
    maintainer_email='111019208+STinjaca@users.noreply.github.com',
    description='Juego Veo veo con NAO V6',
    license='Uso académico con atribución: citar el proyecto y conservar los créditos (README.md § Licencia, CREDITS.md)',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'game_manager = veoveo.nodes.game_manager:main',
            'fake_renderer = veoveo.nodes.fake_renderer:main',
            'behavior_renderer = veoveo.nodes.behavior_renderer:main',
            'vision_node = veoveo.nodes.vision_node:main',
            'event_logger = veoveo.nodes.event_logger:main',
            'calibrar = veoveo.nodes.calibrar:main',
            'fake_joint_states = veoveo.nodes.fake_joint_states:main',
            'guardian_driver = veoveo.nodes.guardian_driver:main',
        ],
    },
)
