# Ping Monitor

A real-time network ping monitor built with PyQt5. Paste in a list of IPs or hostnames and watch live status, latency, and success rates update every second — no subprocess spawning, no ping.exe popups.

---

## Features

- **Raw ICMP via icmplib** — no `ping.exe` subprocess spawning. Each ping is a direct socket call, eliminating false drops under high host counts and removing console popup windows entirely.
- **Scales to hundreds of hosts** — thread pool architecture (`ThreadPoolExecutor`) dispatches all pings concurrently. Pool size is tunable from the UI.
- **Live sparkline history** — each row shows the last 30 pings as a color-coded bar chart. Green = fast, yellow = marginal, red = slow, purple = drop.
- **Adjustable poll interval** — dropdown from 0.5s to 5s, applied instantly to all running hosts without restarting.
- **Sortable columns** — click any column header (Host, Status, Latency, Success %, Pings) to sort ascending or descending. The sparkline column follows. Active sort direction shown with ▲ / ▼.
- **Per-host stats** — success percentage, total ping count, and last latency tracked independently per host from the moment monitoring starts.
- **Export to CSV** — snapshot all current stats to a timestamped CSV file at any time without stopping monitoring.
- **Dark theme** — styled with a Catppuccin-inspired dark palette. No system theme dependency.
- **Cross-platform ICMP** — Windows uses the `WinIcmpSendEcho` API (no admin required). Linux/Mac uses privileged raw sockets with automatic fallback to unprivileged UDP ICMP.

---

## Install

One-time setup:

```bash
python -m venv pingmonitor
pip install PyQt5 icmplib
```

After that, just double-click **`start.bat`** to launch.

```bat
@echo off
start cmd /c "Scripts\activate && python main.py"
```

> **Linux / Mac note:** Raw ICMP requires elevated privileges for the lowest latency mode.
> Run with `sudo` or grant the binary `cap_net_raw` to use privileged mode.
> Without it, the tool falls back to unprivileged UDP ICMP automatically — results are still accurate.

---

## Usage

1. Paste one IP or hostname per line into the left pane. Lines starting with `#` are ignored.
2. Set your desired poll interval and pool size.
3. Click **Start**. Hosts are added to the table and begin pinging immediately.
4. Click a column header to sort. Click again to reverse.
5. Click **Export CSV** at any time to save a snapshot.
6. Click **Stop** to pause. Click **Clear** to reset everything.


You can paste additional hosts and click **Start** again while monitoring is active — new hosts are added without resetting existing ones.
