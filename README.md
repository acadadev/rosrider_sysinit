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
    ├── etc/ros/autobot/<name>_upstart.d/installed_files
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
Both have `var/lib/systemd/linger/can`, an empty file that turns on
lingering for `can` (see [Linger for can](#linger-for-can)).
Both have `boot/firmware/config.txt`, the Raspberry Pi firmware config (see
[Boot config](#boot-config)).
duckiebot also has its sudo, polkit and udev rules, and the five-minute
loggers (see [Permissions and loggers](#permissions-and-loggers)), and
`usr/local/sbin/rosrider-radio` (see [Radio silence](#radio-silence)).

## A service

Each ROS service is four files and a directory, all named after the service:

| File | Owner, mode | What it is |
|---|---|---|
| `/lib/systemd/system/<name>_upstart.service` | root, 644 | The systemd unit: ordering, user, the start script |
| `/usr/sbin/<name>_upstart-start` | root, 755 | Sources ROS and the workspace, sets the ROS environment, runs `ros2 launch` |
| `/usr/sbin/<name>_upstart-stop` | root, 755 | Stops the launch by its PID (see [Notes](#notes)) |
| `/etc/ros/autobot/<name>_upstart.d/` | 755 | The job directory |
| `/etc/ros/autobot/<name>_upstart.d/installed_files` | 600 | The list of the files above |

The names must end in `_upstart` and the job directory must exist:
[capcom](https://github.com/acadadev/capcom) finds a robot's services by
scanning `/etc/ros/autobot/*_upstart.d`.

The layout comes from `robot_upstart`. That package is no longer maintained
and is not used any more: these files are written and kept by hand, following
its output.

The job directories live in `/etc/ros/autobot`. `robot_upstart` put them in
`/etc/ros/<ros distro>` (`/etc/ros/jazzy`); they were moved on 2026-12-08 so
the path names this setup, not the ROS release (`/opt/ros/jazzy`, the ROS
install, is unchanged). The start scripts set `JOB_FOLDER` to their job
directory, but nothing reads it.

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
- **Linger for `can`:** required on every robot, see
  [Linger for can](#linger-for-can).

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
| `fximu3` | disabled | `fximu_driver fximu_node.launch.py` (fximu_ws) | rosrider, lidar |
| `ekf` | disabled | `rosrider_node ekf.launch.py` | rosrider, lidar, state, fximu3 |

`fximu3` is the FXIMU3 IMU board's driver (`/dev/fximu`). `/etc/udev/rules.d/71-fximu3-dfu.rules`
(root, 644) opens the board's USB DFU boot loader (`1cbe:00ff`) to every user, for firmware updates
with `fximu3_update.py`.

caretta runs a PREEMPT_RT kernel (`linux-raspi-realtime`; `/sys/kernel/realtime`
is 1). `rosrider` is its one real-time service:

```
CPUSchedulingPolicy=fifo
CPUSchedulingPriority=40
```

systemd sets this as root before it switches to `can`, so no rtprio limit or
code change is needed, and every process and thread of the launch inherits it:
`rosrider_node` (its 20 Hz I2C loop to the board), `twist_mux` (the `cmd_vel`
path to it) and the launcher. Priority 40 is above every ordinary process
(nav2, slam_toolbox, the lidar driver) and below the kernel's interrupt
threads (FIFO 50): the node waits on the I2C interrupt for every transfer, so
interrupts must always run first. The kernel's RT throttling
(`sched_rt_runtime_us` 950000) keeps 5% of each CPU for normal tasks even if a
FIFO thread spins. Check:

```bash
ps -Lo cls,rtprio,comm -p $(pgrep -x rosrider_node) | sort | uniq -c   # FF 40
```

### duckiebot

ROS_DOMAIN_ID 1, ROBOT_MODEL duckiebot.

| Service | At boot | Launches | Wants |
|---|---|---|---|
| `rosrider` | enabled | `rosrider_node rosrider_node.launch.py` | |
| `state` | enabled | `rosrider_node state_publisher.launch.py` | rosrider |
| `cam` | enabled | `rosrider_image libcam.launch.py` | rosrider |
| `april` | enabled | `rosrider_image april.launch.py` | rosrider, cam |
| `commander` | enabled | `rosrider_image card_commander.launch.py` | rosrider, cam |
| `carpet_localization` | enabled | `rosrider_image carpet_localization.launch.py` | rosrider, cam, april |
| `carpet_driver` | enabled | `rosrider_image carpet_driver.launch.py` (the mat's loop) | rosrider, cam, april, carpet_localization |
| `follow` | disabled | `rosrider_image follow.launch.py` | rosrider, cam, april |
| `fximu2` | enabled | `fximu2_driver fximu2.launch.py` (workspace `/home/can/fximu2_ws`) | |

`carpet_driver` and `follow` are alternative programs: run one at a time.
The loop (`carpet_localization`, `carpet_driver`) is the boot program; the
PROGRAM FOLLOW card switches to `follow`, PROGRAM LOOP back (`program_switcher`
in `commander`). At boot the driver waits for the START card, taking itself to
be parked on DOCK 0 until it sees a tag.
Starting `carpet_driver` pulls in `carpet_localization`.

`cam` preloads a locally built libcamera from `/usr/local/lib`
(`LD_PRELOAD` in its start script).

Packages come from `/home/can/rosrider_ws` unless a workspace is named.

`fximu2` is the FXIMU2 IMU board's driver (`/dev/fximu`, `/imu/data`, `/imu/mag`); it
needs nothing else running, so it waits only for the network and `ros-timesync`.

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

**After a dongle reset, restart ROS.** ROS 2 nodes find each other through
the multicast group `239.255.0.1`, joined on each interface when the node
starts. When the dongle drops off USB and comes back (caretta's over-current
resets, 2026-12-05 and 2026-12-08), its new interface has no such
membership. Every node keeps running and ssh and ping work, but the laptop
discovers none of them: capcom shows the services `RUNNING` and STATUS
`LOS`. Check, on the robot:

```bash
journalctl -k -b | grep -i -e over-current -e "usb disconnect"
ip maddr show dev $(basename /sys/class/net/wl*) | grep 239.255.0.1   # nothing: lost
```

Restart the running ROS services (capcom: `A`, then `R`) or reboot. Nothing
restarts them automatically.

## Boot config

`/boot/firmware/config.txt` is the Raspberry Pi firmware config, read at
boot. The two robots share most of it; they differ in:

| Setting | caretta (Pi 5) | duckiebot (Pi 4) |
|---|---|---|
| `[pi5] arm_freq` | 2400 | 2000 (no effect on a Pi 4) |
| `start_x=1` | yes | no |
| `dtoverlay=ov9281` (camera) | no | yes |

Both turn off the onboard Wi-Fi and Bluetooth (`disable-wifi`,
`disable-bt`): the robots use the USB dongle.

**USB current.** `usb_max_current_enable=1` is in the `[pi5]` section of
both. On a Pi 5 the firmware limits all USB ports together to 600 mA unless
the supply announces 5 A; caretta's supply reports 3 A
(`/proc/device-tree/chosen/power/max_current` = 3000), so without this line
the Wi-Fi dongle tripped the limit and reset (over-current, 2026-12-08). With
it the limit is 1.6 A. On duckiebot (Pi 4) the line does nothing: a Pi 4
always allows 1.2 A for its USB ports. It is there so the files stay alike.

Check, on a Pi 5:

```bash
vcgencmd get_config usb_max_current_enable    # usb_max_current_enable=1
journalctl -k -b | grep -i over-current       # nothing
```

Changes take effect at the next reboot. The file is on the FAT boot
partition, so its mode on the robot is 755 whatever it is in the repo.

## Linger for can

Every ROS node runs as `can` (uid 1000), and Fast DDS keeps its same-host
transport in shared memory owned by `can` (`/dev/shm/fastrtps_*`). logind
has `RemoveIPC=yes` (the default): when a user's last login session ends, it
deletes every shared-memory file that user owns, whoever created it. Without
linger, `can`'s last ssh session closing (capcom, scripts from the laptop)
wiped Fast DDS's segments under the running nodes. Nodes on the robot then
stopped hearing each other while UDP to the laptop kept working: on caretta
this looked like nav2/slam freezing (TF stamps frozen, bond timeouts).

With linger, `can`'s user manager stays up from boot, its "last session"
never ends, and nothing is removed. Both robots have it:

```bash
sudo loginctl enable-linger can          # creates /var/lib/systemd/linger/can
loginctl show-user can -p Linger         # Linger=yes
```

A new robot needs this before its ROS services are trusted. The other fix,
`RemoveIPC=no` in a `/etc/systemd/logind.conf.d/` drop-in, works too; these
robots use linger.

## Power off before cutting power

Shut a robot down before its battery or supply is disconnected, and wait
until it no longer answers ping (or its green activity LED stays off):

```bash
sudo poweroff        # or capcom: P, then P (it stops the ROS services first)
```

The SD card keeps recent writes in memory for a few seconds. On 2026-12-11
duckiebot lost power seconds after a `git pull`: `duckiebot.yaml`
(rosrider_node's settings) and five git objects were left empty, so `git
pull` failed, and a rebuild would have installed the empty settings. The
fix was a fresh clone.

After `git pull` or `colcon build`, run `sync` if the power might go. After
an unplanned power loss, check the workspace before building:

```bash
cd ~/rosrider_ws/src/rosrider && git status && git fsck   # an emptied file shows as modified
```

## Radio silence

duckiebot only. The WING ATTACK PLAN R card (tag 585) puts the robot in radio
silence, the OPA111 card (tag 586) ends it. Both work as soon as they are
seen, no holding up. rosrider_image's
`program_switcher.py` runs `sudo -n /usr/local/sbin/rosrider-radio off` or
`on`.

Silence is a firewall, not the interface going down: the dongle stays
associated and keeps its address, so DDS on the robot sees no change. The
running program goes on and the robot's nodes keep talking to each other.
Nothing from another host comes in over Wi-Fi and nothing goes out over the
air: ssh, the laptop's ROS nodes, capcom and the joystick are cut until
OPA111, the REBOOT card (524) or a reboot. Nothing is saved, so a reboot
always ends it.

- in: an iptables and ip6tables chain `RADIO_OFF` on INPUT for every `wl*`
  interface. Packets with the robot's own address as source are let in: the
  robot's own multicast (DDS discovery) comes back to it on the Wi-Fi
  interface. DHCP replies are let in, so the lease is renewed.
- out: a tc `clsact` egress filter on every `wl*` interface drops all but
  DHCP. tc sees only what goes on the air; an iptables OUTPUT drop would also
  drop the looped-back copy of the robot's own multicast, and with it
  discovery on the robot.

Tested on echo in two network namespaces (2026-12-12): with silence on, the
robot's nodes kept talking and a node started during silence still found
the others, the other side got nothing and ping failed. With it off again,
traffic came back within 12 s.

Installed on duckiebot on 2026-12-12, with the `can-power` line that lets
`can` run it. To install it again, from this folder, as root on the robot:

```bash
visudo -cf duckiebot/etc/sudoers.d/can-power
```

```bash
install -o root -g root -m 755 duckiebot/usr/local/sbin/rosrider-radio /usr/local/sbin/
```

```bash
install -o root -g root -m 440 duckiebot/etc/sudoers.d/can-power /etc/sudoers.d/
```

Check it as `can`, the user the card programs run as:

```bash
sudo -n /usr/local/sbin/rosrider-radio status    # on or off
```

By hand on the robot: `sudo rosrider-radio on` ends silence. Running `off`
over ssh cuts that ssh session too; the robot is then reached only by the
OPA111 or REBOOT card, or a reboot.

If the dongle resets during silence (USB over-current), the tc part goes with
the old device: run `off` again, or `on`, and see the note under
[Wi-Fi power save](#wi-fi-power-save) on restarting ROS.

## Trimmed system packages

duckiebot, 2026-12-12. Ubuntu Server's image carries services a robot does
not use; these were taken off, step by step:

| What | How | Why |
|---|---|---|
| `snapd` | purged (`apt purge snapd`) | The only snap was snapd itself; it added boot time and refreshed in the background |
| `modemmanager` | purged | No modem; it probes new serial devices |
| `lttng-sessiond.service` | disabled and masked, package kept | ROS 2 tracing daemon, not used. `lttng-tools` stays: `ros-jazzy-tracetools` depends on it, purging it takes ROS along |
| `packagekit.service` | disabled and masked, package kept | Desktop package helper, not used. Purging `packagekit` also takes the `ubuntu-server` and `ubuntu-server-raspi` metapackages, after which `apt autoremove` would strip the base system |

Undo a mask with `systemctl unmask <unit>`. Kept on purpose: `sysstat`, and
the automatic updates (`unattended-upgrades`, the `apt-daily` timers).

`apt autoremove` would now take `libmbim-utils`, `libqmi-utils`,
`squashfs-tools`, `usb-modeswitch` and `usb-modeswitch-data`, leftovers of
the two purged packages. **Never autoremove `usb-modeswitch`:** the Wi-Fi
dongle powers up as a virtual CD drive (Realtek `0bda:1a2b`, see
[Wi-Fi power save](#wi-fi-power-save): the USB mode switch), and
`usb-modeswitch`'s rule for `0bda:1a2b` turns it into the Wi-Fi adapter
(`35bc:0108`). Without it the robot can boot with no Wi-Fi, the only way in.
Mark both as installed by hand, so autoremove leaves them:

```bash
apt-mark manual usb-modeswitch usb-modeswitch-data
```

## Permissions and loggers

On duckiebot. Git does not keep these owners and modes; set them when
installing.

| File | Owner, mode | What it does |
|---|---|---|
| `/etc/sudoers.d/can-power` | root, 440 | `can` may reboot, power off and run `rosrider-radio off`, `on`, `status` without a password |
| `/usr/local/sbin/rosrider-radio` | root, 755 | Radio silence on and off (see [Radio silence](#radio-silence)). Root-owned: `can` runs it as root |
| `/etc/sudoers.d/can-systemctl` | root, 440 | `can` may run any `systemctl` command as root without a password |
| `/etc/polkit-1/rules.d/50-autobot-programs.rules` | root, 644 | `can` may start, stop and restart the program services, for switching programs by card |
| `/etc/udev/rules.d/71-fximu2-dfu.rules` | root, 644 | Opens the FXIMU2's USB DFU boot loader (`1cbe:00ff`) to every user, for firmware updates with `fximu2_update.py` / `dfu-util` |
| `/etc/udev/rules.d/80-video-group-override.rules` | root, 600 | Opens the video and DMA devices to every user |
| `/etc/udev/rules.d/97-ttyama.rules` | root, 600 | Opens the serial port `ttyAMA0` to every user |
| `/etc/udev/rules.d/98-i2c.rules` | root, 600 | Opens the I2C buses (the ROSRider board) to every user |
| `/etc/udev/rules.d/99-camera-media.rules` | root, 644 | Media devices: group `video` only (read after 80, so it wins there) |
| `/etc/udev/rules.d/99-usb-serial.rules` | root, 600 | Names the FXIMU's serial port `/dev/fximu` |
| `/var/spool/cron/crontabs/can` | can:crontab, 600 | `can`'s crontab: runs the two loggers every 5 minutes |
| `/home/logs/log_pmic.py` | can, 700 | Adds the Pi's temperature, clock, throttling and voltages to `/home/logs/pmic/<host>_pmic.csv` |
| `/home/logs/log_bus_voltage.sh`, `.py` | can, 700 and 775 | Adds the robot's bus voltage, from `/rosrider/diagnostics`, to `/home/logs/rosrider/<host>_bus_voltage.csv` |

Only the loggers' scripts are in this repo, not the logs they write. Install
the crontab with `crontab -u can var/spool/cron/crontabs/can`. Check a sudo
rule with `visudo -cf <file>` before installing it.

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
   mkdir -p /etc/ros/autobot/<name>_upstart.d
   cp etc/ros/autobot/<name>_upstart.d/installed_files /etc/ros/autobot/<name>_upstart.d/
   chmod 600 /etc/ros/autobot/<name>_upstart.d/installed_files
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
- **`~can/bin/status`** on each robot (not in this repo) lists the services
  from `/etc/ros/autobot/*_upstart.d` with their enabled/active state.
