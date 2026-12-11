#!/usr/bin/env bash
source /opt/ros/jazzy/setup.bash
#
[ -f /home/can/rosrider_ws/install/setup.bash ] && source /home/can/rosrider_ws/install/setup.bash
#
export ROS_DOMAIN_ID=1
#
/usr/bin/python3 /home/logs/log_bus_voltage.py
