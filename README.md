# rosrider_sysinit

How the ROS 2 nodes on ROSRider robots start at boot: every systemd unit,
start / stop script and job directory, exactly as installed on each robot.

This repo is the reference and documentation for packaging. It is not
deployed by any tool. The files here are kept identical to the files on the
robots: change a robot, then bring its copy here up to date (or the other way
round), so the two never drift.

## Layout

One folder per robot. Inside it, every file sits at its path on the robot's
filesystem:

```
caretta/                         Raspberry Pi 5, nav2 + slam_toolbox, ROS_DOMAIN_ID 2
duckiebot/                       Raspberry Pi 4, camera + AprilTags, ROS_DOMAIN_ID 1
└── <robot>/
    ├── etc/ros/jazzy/<name>_upstart.d/installed_files
    ├── lib/systemd/system/<name>_upstart.service
    └── usr/sbin/<name>_upstart-start
        usr/sbin/<name>_upstart-stop
```

So `caretta/lib/systemd/system/nav2_upstart.service` is
`/lib/systemd/system/nav2_upstart.service` on caretta.

Besides the services, each robot has `etc/chrony/chrony.conf`, and duckiebot
has `etc/systemd/system/ros-timesync.service` and
`usr/local/sbin/ros-timesync` (see [Time sync](#time-sync)). Both have
`etc/systemd/system/wifi-powersave-off.service` and
`usr/local/sbin/wifi-powersave-off` (see [Wi-Fi power save](#wi-fi-power-save)).

## A service

Each ROS service is four files and a directory, all named after the service:

| File | Owner, mode | What it is |
|---|---|---|
| `/lib/systemd/system/<name>_upstart.service` | root, 644 | The systemd unit: ordering, user, the start script |
| `/usr/sbin/<name>_upstart-start` | root, 755 | Sources ROS and the workspace, sets the ROS environment, runs `ros2 launch` |
| `/usr/sbin/<name>_upstart-stop` | root, 755 | Stops the launch by its PID (see [Notes](#notes)) |
| `/etc/ros/jazzy/<name>_upstart.d/` | 755 | The job directory |
| `/etc/ros/jazzy/<name>_upstart.d/installed_files` | 600 | The list of the files above |

The names must end in `_upstart` and the job directory must exist:
[capcom](https://github.com/acadadev/capcom) finds a robot's services by
scanning `/etc/ros/jazzy/*_upstart.d`.

The layout comes from `robot_upstart`. That package is no longer maintained
and is not used any more: these files are written and kept by hand, following
its output.

### Conventions

Every unit follows these; keep them when adding a service.

- **Runs as the robot user:** `User=can` and `Group=can` in the unit. systemd
  switches user before the start script runs, so nodes get `can`'s groups
  (i2c, dialout, video, gpio, realtime, ...) and `HOME=/home/can`. The start
  scripts don't change user themselves.
- **Stop timeout:** `TimeoutStopSec=15`. A node that hangs on shutdown is
  killed after 15 s, not systemd's default 90 s.
- **Dependencies:** `Wants=` and `After=` name the services a node needs,
  so starting one starts what it depends on, in order.
- **Time first:** nodes start after the robot's time sync (see
  [Time sync](#time-sync)), so ROS timestamps agree with the laptop.
- **`installed_files`** lists the unit, both scripts, the job directory and
  itself. It does not list the `multi-user.target.wants` symlink, which only
  exists while the service is enabled.

## Robots

### caretta

ROS_DOMAIN_ID 2, ROBOT_MODEL caretta.

| Service | At boot | Launches | Wants |
|---|---|---|---|
| `rosrider` | enabled | `rosrider_node rosrider_node.launch.py` | |
| `lidar` | enabled | `ldlidar_stl_ros2 ld19.launch.py` (ldlidar_ws) | rosrider |
| `state` | enabled | `rosrider_node state_publisher.launch.py` | rosrider, lidar |
| `slam2` | enabled | `rosrider_nav rosrider_slam.launch.py` | rosrider, lidar, state |
| `nav2` | enabled | `rosrider_nav rosrider_nav.launch.py use_twist_mux:=true` | rosrider, lidar, state |
| `carto` | disabled | `rosrider_cartographer cartographer_noimu.launch.py` | rosrider, lidar, state |
| `fximu` | disabled | `fximu_driver fximu_node.launch.py` (fximu_ws) | rosrider, lidar |
| `ekf` | disabled | `rosrider_node ekf.launch.py` | rosrider, lidar, state, fximu |

### duckiebot

ROS_DOMAIN_ID 1, ROBOT_MODEL duckiebot.

| Service | At boot | Launches | Wants |
|---|---|---|---|
| `rosrider` | enabled | `rosrider_node rosrider_node.launch.py` | |
| `state` | enabled | `rosrider_node state_publisher.launch.py` | rosrider |
| `cam` | enabled | `rosrider_image libcam.launch.py` | rosrider |
| `april` | enabled | `rosrider_image april.launch.py` | rosrider, cam |
| `commander` | enabled | `rosrider_image card_commander.launch.py` | rosrider, cam |
| `localization` | disabled | `rosrider_image april_localization.launch.py` | rosrider, cam, april |
| `racetrack` | disabled | `rosrider_image racetrack.launch.py` | rosrider, cam, april, localization |
| `follow` | disabled | `rosrider_image follow.launch.py` | rosrider, cam, april, localization |

`racetrack` and `follow` are alternative programs: run one at a time.
Starting either pulls in `localization`.

`cam` preloads a locally built libcamera from `/usr/local/lib`
(`LD_PRELOAD` in its start script).

Packages come from `/home/can/rosrider_ws` unless a workspace is named.

## Time sync

The laptop is the robots' time server, by IP address, not by name: the
robots must not depend on mDNS to find their clock. Both robots have the same
`/etc/chrony/chrony.conf`:

```
server 192.168.0.100 prefer iburst minpoll 2 maxpoll 2 xleave trust
```

The Ubuntu pools are listed as `noselect`, so chrony only ever syncs to the
laptop. **When the laptop gets another address (a new place, a new network),
change this line on both robots** and restart chrony
(`systemctl restart chrony`). Nothing else holds the address.

The two robots treat time differently on purpose.

**caretta must have the right time.** Every unit runs
`ExecStartPre=/usr/bin/chronyc waitsync 60 0.1`: the node waits until chrony
is synchronised to the laptop (up to 60 tries, 10 minutes) before it starts.

**duckiebot never waits long for time.** Its units start after
`ros-timesync.service`, which runs `/usr/local/sbin/ros-timesync`. The script
reads the laptop's address from the `server ... prefer` line in `chrony.conf`,
waits up to 20 s for it to be chrony's selected source, and then lets
everything start, synced or not. Without a time server, duckiebot runs on its
own clock (it has no RTC, so that clock is wrong). The result is in the log:

```bash
journalctl -b -u ros-timesync
```

## Wi-Fi power save

Both robots use a USB Wi-Fi dongle (Realtek RTL8852BU, USB ID `35bc:0108`,
out-of-tree `8852bu` driver built with DKMS from `~can/src/rtl8852bu-*`). With
power save on, the radio sleeps between beacons: latency spikes and lost
multicast, which breaks DDS discovery. Power save must be off.

The driver honours `iw dev <if> set power_save off`, but a one-shot unit at
boot does not keep it off:

- The interface is named after the dongle's MAC (`wlx<mac>`), so a unit that
  names it breaks when the dongle is swapped. duckiebot had such a unit,
  `wifi-powersave-off.service` for `wlx74da38dc6b89`, and a udev rule for an
  Edimax dongle (`7392:c822`); both were left over from an old dongle and
  removed on 2026-12-08 (backup in `/root/wifi-powersave-backup-20261208.tar`).
- It ran at `network-online.target`, which can come before wpa_supplicant has
  finished connecting.
- After a reconnect or a USB reset of the dongle (caretta has had over-current
  resets), the interface comes back with power save on, and a boot unit does
  not run again.

- A networkd-dispatcher hook (`routable.d`) was tried on 2026-12-08 and did
  not work on duckiebot: networkd-dispatcher only ran it for interfaces that
  existed when it started, and duckiebot's dongle appears later (its driver
  loads at about 20 s, after a USB mode switch).

So `wifi-powersave-off.service` runs `/usr/local/sbin/wifi-powersave-off`, a
loop that checks every wireless interface every 10 s and turns power save off
where it is on. It needs no interface name and no network event, and it
catches a late dongle, a swapped dongle, reconnects and USB resets. It logs
only when it had to turn power save off:

```bash
journalctl -b -u wifi-powersave-off   # wlx...: turned power save off, now: Power save: off
iw dev $(basename /sys/class/net/wl*) get power_save
```

On duckiebot, journal lines from before chrony steps the clock (about 28 s
after boot; the Pi 4 has no RTC) can go missing, so the boot-time line may
not be there; `iw ... get power_save` is the check.

USB autosuspend is already off for the dongle (`power/control` is `on`), so
there is no udev rule for it.

## Adding a service

1. Copy an existing service's three files under the new name, for example
   from `state`, and change the name everywhere inside them, the
   `ros2 launch` line, and the unit's `Description`, `Wants` and `After`.
2. Install on the robot, as root:

   ```bash
   cp lib/systemd/system/<name>_upstart.service /lib/systemd/system/
   cp usr/sbin/<name>_upstart-start usr/sbin/<name>_upstart-stop /usr/sbin/
   chown root:root /lib/systemd/system/<name>_upstart.service /usr/sbin/<name>_upstart-*
   chmod 644 /lib/systemd/system/<name>_upstart.service
   chmod 755 /usr/sbin/<name>_upstart-*
   mkdir -p /etc/ros/jazzy/<name>_upstart.d
   cp etc/ros/jazzy/<name>_upstart.d/installed_files /etc/ros/jazzy/<name>_upstart.d/
   chmod 600 /etc/ros/jazzy/<name>_upstart.d/installed_files
   systemctl daemon-reload
   systemctl enable --now <name>_upstart     # or just start, to keep it off at boot
   ```

3. Check it: `systemd-analyze verify /lib/systemd/system/<name>_upstart.service`
   and `systemctl status <name>_upstart`.
4. Copy the files into this repo under the robot's folder.

## Checking a robot against the repo

```bash
cd caretta
sha256sum $(find . -type f | sed 's#^\./##') > /tmp/repo.sum
ssh root@next "cd / && sha256sum $(find . -type f | sed 's#^\./##' | tr '\n' ' ')" | diff /tmp/repo.sum -
```

No output means every file on the robot matches the repo.

## Notes

- **Why `User=can` and not `setpriv`:** the start scripts used to drop to
  `can` themselves with `setpriv`. On duckiebot the camera node crashed when
  started that way, and running it with systemd's `User=can` fixed it. On
  caretta `setpriv --reuid can` left every node in group `root` without `can`'s
  other groups. Since December 2026 every service uses `User=can`.
- **Logs** go to the journal (`journalctl -u <name>_upstart`); `ROS_LOG_DIR`
  is `/tmp`. Each start script writes its launch PID to
  `/tmp/<name>_upstart.pid`.
- **The stop scripts are not used by systemd:** the units have no
  `ExecStop=`, so systemd stops a service by signalling every process in its
  cgroup. The scripts stop a launch by hand.
