import os
from glob import glob

from setuptools import setup

package_name = 'wondermeet_engineai_mqtt'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        (os.path.join('share', package_name, 'launch'), glob('launch/*.launch.py')),
        (os.path.join('share', package_name, 'config'), glob('config/*.yaml')),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='WonderMeet',
    maintainer_email='devnull@example.com',
    description='WonderMeet PM01 read-only telemetry bridge and independent MQTT control bridge.',
    license='Proprietary',
    extras_require={'test': ['pytest']},
    entry_points={
        'console_scripts': [
            'pm01_telemetry_node = wondermeet_engineai_mqtt.telemetry_node:main',
            'pm01_control_node = wondermeet_engineai_mqtt.control_node:main',
        ],
    },
)
