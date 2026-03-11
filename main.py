#!/usr/bin/env python3
"""
Ping Monitor - PyQt5
Uses icmplib raw ICMP (no subprocess spawning) via a ThreadPoolExecutor.
Windows: uses WinIcmpSendEcho API - no admin required.
Linux/Mac: tries privileged raw socket, falls back to unprivileged UDP ICMP.
"""

import sys
import csv
import platform
from datetime import datetime
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed

from icmplib import ping as icmp_ping, SocketPermissionError

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QSplitter, QTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QLabel, QAbstractItemView, QComboBox, QFileDialog, QSpinBox
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal
from PyQt5.QtGui import QFont, QColor, QPalette


# ─── Constants ────────────────────────────────────────────────────────────────

HISTORY_LEN  = 60
POOL_WORKERS = 256       # raw ICMP is cheap - no process overhead

COL_HOST    = 0
COL_STATUS  = 1
COL_LATENCY = 2
COL_PCT     = 3
COL_COUNT   = 4
COL_HISTORY = 5

DARK_BG  = "#1e1e2e"
PANEL_BG = "#252535"
BORDER   = "#3a3a5c"
TEXT_FG  = "#cdd6f4"
ACCENT   = "#89b4fa"
GREEN    = "#a6e3a1"
RED      = "#f38ba8"
YELLOW   = "#f9e2af"
MUTED    = "#6c7086"

INTERVAL_OPTIONS = [0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.0]

# Detect whether privileged raw ICMP is available once at startup
def _check_privileged() -> bool:
    if platform.system().lower() == "windows":
        return False   # Windows always uses WinIcmpSendEcho regardless
    try:
        icmp_ping("127.0.0.1", count=1, timeout=1, privileged=True)
        return True
    except SocketPermissionError:
        return False

_PRIVILEGED = _check_privileged()


# ─── Raw ICMP ping (called from pool threads) ─────────────────────────────────

def _do_ping(host: str):
    """Returns (host, success, latency_ms). Pure socket I/O, no subprocess."""
    try:
        result = icmp_ping(
            host,
            count=1,
            timeout=1,
            privileged=_PRIVILEGED,
        )
        if result.is_alive:
            return host, True, result.avg_rtt
    except Exception:
        pass
    return host, False, 0.0


# ─── Scheduler Thread ─────────────────────────────────────────────────────────

class PingScheduler(QThread):
    batch_result = pyqtSignal(list)   # list of (host, success, latency)

    def __init__(self, pool_size: int):
        super().__init__()
        self._hosts:       list[str] = []
        self._interval_ms: int       = 1000
        self._active:      bool      = False
        self._pool_size:   int       = pool_size

    def set_hosts(self, hosts: list[str]):
        self._hosts = list(hosts)

    def set_interval(self, ms: int):
        self._interval_ms = ms

    def run(self):
        self._active = True
        with ThreadPoolExecutor(max_workers=self._pool_size) as pool:
            while self._active:
                hosts = list(self._hosts)
                if not hosts:
                    self.msleep(200)
                    continue

                futures = {pool.submit(_do_ping, h): h for h in hosts}
                results = []
                for future in as_completed(futures):
                    if not self._active:
                        break
                    try:
                        results.append(future.result())
                    except Exception:
                        results.append((futures[future], False, 0.0))

                if self._active and results:
                    self.batch_result.emit(results)

                self.msleep(self._interval_ms)

    def stop(self):
        self._active = False
        self.wait(4000)


# ─── Sparkline Label ──────────────────────────────────────────────────────────

class SparkLabel(QLabel):
    BARS = " ▁▂▃▄▅▆▇█"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTextFormat(Qt.RichText)
        self.setFont(QFont("Consolas", 9))
        self.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setStyleSheet("background: transparent; padding-left: 4px;")

    def update_history(self, history: deque, max_ms: float):
        if not history:
            self.setText("")
            return
        chars = []
        for (ok, ms) in list(history)[-30:]:
            if not ok:
                chars.append('<span style="color:#b4a0e5">█</span>')
            else:
                ratio = min(ms / max(max_ms, 1), 1.0)
                bar   = self.BARS[int(ratio * (len(self.BARS) - 1))]
                color = GREEN if ratio < 0.5 else YELLOW if ratio < 0.85 else RED
                chars.append('<span style="color:%s">%s</span>' % (color, bar))
        self.setText("".join(chars))


# ─── Main Window ──────────────────────────────────────────────────────────────

class PingMonitor(QMainWindow):

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Ping Monitor")
        self.resize(1150, 720)
        self._stats:     dict[str, dict]       = {}
        self._sparks:    dict[str, SparkLabel] = {}
        self._scheduler: PingScheduler | None  = None
        self._sort_col:  int                   = -1
        self._sort_asc:  bool                  = True
        self._build_ui()
        self._apply_style()

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        root   = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        self.setCentralWidget(root)

        header = QLabel("Ping Monitor")
        header.setFont(QFont("Consolas", 14, QFont.Bold))
        header.setStyleSheet(f"color: {ACCENT};")
        layout.addWidget(header)

        splitter = QSplitter(Qt.Horizontal)
        layout.addWidget(splitter, stretch=1)

        # Left pane
        left = QWidget()
        lv   = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 6, 0)
        lv.setSpacing(6)

        lv.addWidget(QLabel("Paste IPs (one per line):"))
        self.ip_input = QTextEdit()
        self.ip_input.setPlaceholderText("8.8.8.8\n1.1.1.1\n192.168.1.1")
        self.ip_input.setFont(QFont("Consolas", 10))
        self.ip_input.setFixedWidth(230)
        lv.addWidget(self.ip_input, stretch=1)

        # Interval
        iv_row = QHBoxLayout()
        iv_row.addWidget(QLabel("Interval:"))
        self.interval_cb = QComboBox()
        for v in INTERVAL_OPTIONS:
            self.interval_cb.addItem(f"{v:g} s", userData=int(v * 1000))
        self.interval_cb.setCurrentIndex(1)
        self.interval_cb.currentIndexChanged.connect(self._on_interval_changed)
        iv_row.addWidget(self.interval_cb)
        lv.addLayout(iv_row)

        # Pool size
        pool_row = QHBoxLayout()
        pool_row.addWidget(QLabel("Pool size:"))
        self.pool_spin = QSpinBox()
        self.pool_spin.setRange(10, 1024)
        self.pool_spin.setValue(POOL_WORKERS)
        self.pool_spin.setToolTip(
            "Max concurrent ICMP threads.\n"
            "Raw ICMP is cheap - 256+ is fine for large host lists."
        )
        pool_row.addWidget(self.pool_spin)
        lv.addLayout(pool_row)

        # Mode indicator
        mode = "raw ICMP (privileged)" if _PRIVILEGED else \
               "ICMP API" if platform.system().lower() == "windows" else \
               "UDP ICMP (unprivileged)"
        mode_lbl = QLabel(f"Mode: {mode}")
        mode_lbl.setStyleSheet(f"color: {MUTED}; font-size: 10px;")
        lv.addWidget(mode_lbl)

        # Buttons
        btn_row = QHBoxLayout()
        self.btn_start = QPushButton("Start")
        self.btn_stop  = QPushButton("Stop")
        self.btn_clear = QPushButton("Clear")
        for b in (self.btn_start, self.btn_stop, self.btn_clear):
            b.setFixedHeight(30)
            btn_row.addWidget(b)
        lv.addLayout(btn_row)

        self.btn_export = QPushButton("Export CSV")
        self.btn_export.setFixedHeight(30)
        lv.addWidget(self.btn_export)

        self.btn_start.clicked.connect(self._on_start)
        self.btn_stop.clicked.connect(self._on_stop)
        self.btn_clear.clicked.connect(self._on_clear)
        self.btn_export.clicked.connect(self._on_export_csv)

        splitter.addWidget(left)

        # Right pane
        right = QWidget()
        rv    = QVBoxLayout(right)
        rv.setContentsMargins(6, 0, 0, 0)
        rv.setSpacing(0)

        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(
            ["Host", "Status", "Latency", "Success %", "Pings", "History (last 30)"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().sectionClicked.connect(self._on_header_clicked)
        self.table.horizontalHeader().setCursor(Qt.PointingHandCursor)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.setColumnWidth(COL_HOST,    145)
        self.table.setColumnWidth(COL_STATUS,   70)
        self.table.setColumnWidth(COL_LATENCY,  85)
        self.table.setColumnWidth(COL_PCT,      85)
        self.table.setColumnWidth(COL_COUNT,    65)
        rv.addWidget(self.table)

        splitter.addWidget(right)
        splitter.setSizes([250, 900])

        self._status_lbl = QLabel("Idle")
        self._status_lbl.setStyleSheet(f"color: {MUTED}; font-size: 11px;")
        layout.addWidget(self._status_lbl)

    def _apply_style(self):
        self.setStyleSheet(f"""
            QMainWindow, QWidget {{
                background-color: {DARK_BG};
                color: {TEXT_FG};
            }}
            QTextEdit, QTableWidget {{
                background-color: {PANEL_BG};
                color: {TEXT_FG};
                border: 1px solid {BORDER};
                border-radius: 4px;
                font-family: Consolas, monospace;
                font-size: 11px;
            }}
            QHeaderView::section {{
                background-color: {BORDER};
                color: {TEXT_FG};
                padding: 4px;
                border: none;
                font-weight: bold;
            }}
            QPushButton {{
                background-color: {BORDER};
                color: {TEXT_FG};
                border: 1px solid {BORDER};
                border-radius: 4px;
                padding: 4px 10px;
                font-family: Consolas;
            }}
            QPushButton:hover {{
                background-color: {ACCENT};
                color: {DARK_BG};
            }}
            QComboBox, QSpinBox {{
                background-color: {PANEL_BG};
                color: {TEXT_FG};
                border: 1px solid {BORDER};
                border-radius: 4px;
                padding: 2px 6px;
                font-family: Consolas;
                font-size: 11px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {PANEL_BG};
                color: {TEXT_FG};
                selection-background-color: {BORDER};
            }}
            QSpinBox::up-button, QSpinBox::down-button {{
                background-color: {BORDER};
            }}
            QLabel {{
                color: {TEXT_FG};
                font-family: Consolas;
                font-size: 11px;
            }}
            QSplitter::handle {{
                background: {BORDER};
                width: 2px;
            }}
            QTableWidget::item:selected {{
                background-color: {BORDER};
            }}
        """)

    # ── Actions ───────────────────────────────────────────────────────────────

    def _parse_hosts(self):
        hosts = []
        for line in self.ip_input.toPlainText().splitlines():
            h = line.strip()
            if h and not h.startswith("#"):
                hosts.append(h)
        return list(dict.fromkeys(hosts))

    def _on_start(self):
        hosts = self._parse_hosts()
        if not hosts:
            self._set_status("No valid hosts found.")
            return

        for h in hosts:
            if h not in self._stats:
                self._add_table_row(h)

        if self._scheduler is None or not self._scheduler.isRunning():
            self._scheduler = PingScheduler(pool_size=self.pool_spin.value())
            self._scheduler.batch_result.connect(self._on_batch_result)

        self._scheduler.set_hosts(hosts)
        self._scheduler.set_interval(self.interval_cb.currentData())

        if not self._scheduler.isRunning():
            self._scheduler.start()

        self._set_status(
            f"Monitoring {len(hosts)} host(s) @ {self.interval_cb.currentText()} "
            f"| pool={self.pool_spin.value()}"
        )

    def _on_stop(self):
        if self._scheduler and self._scheduler.isRunning():
            self._scheduler.stop()
            self._scheduler = None
        self._set_status("Stopped.")

    def _on_clear(self):
        self._on_stop()
        self.table.setRowCount(0)
        self._stats.clear()
        self._sparks.clear()
        self._set_status("Cleared.")

    def _on_interval_changed(self):
        if self._scheduler:
            self._scheduler.set_interval(self.interval_cb.currentData())
            self._set_status(f"Interval changed to {self.interval_cb.currentText()}.")

    def _on_export_csv(self):
        if not self._stats:
            self._set_status("Nothing to export.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export CSV",
            f"ping_results_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            "CSV Files (*.csv)"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "Host", "Status", "Last Latency (ms)",
                    "Success %", "Successful Pings", "Total Pings", "Exported At"
                ])
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                for host, st in self._stats.items():
                    r       = st["row"]
                    status  = self.table.item(r, COL_STATUS)
                    latency = self.table.item(r, COL_LATENCY)
                    total   = st["total"]
                    success = st["success"]
                    pct     = f"{(success/total*100):.1f}" if total else "0.0"
                    writer.writerow([
                        host,
                        status.text()  if status  else "—",
                        latency.text() if latency else "—",
                        pct, success, total, ts,
                    ])
            self._set_status(f"Exported {len(self._stats)} host(s) → {path}")
        except Exception as e:
            self._set_status(f"Export failed: {e}")

    # ── Table Management ──────────────────────────────────────────────────────

    def _add_table_row(self, host: str):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._stats[host] = {
            "row": row, "success": 0, "total": 0,
            "history": deque(maxlen=HISTORY_LEN), "max_ms": 100.0,
            "last_latency": 0.0, "last_up": None,
        }
        item = QTableWidgetItem(host)
        item.setFont(QFont("Consolas", 10))
        self.table.setItem(row, COL_HOST, item)
        for col in (COL_STATUS, COL_LATENCY, COL_PCT, COL_COUNT):
            self.table.setItem(row, col, QTableWidgetItem("—"))
        spark = SparkLabel()
        self.table.setRowHeight(row, 22)
        self.table.setCellWidget(row, COL_HISTORY, spark)
        self._sparks[host] = spark

    # ── Batch Result Handler ──────────────────────────────────────────────────

    def _on_batch_result(self, results: list):
        for host, success, latency in results:
            if host not in self._stats:
                continue
            st  = self._stats[host]
            row = st["row"]

            st["total"] += 1
            if success:
                st["success"] += 1
            st["history"].append((success, latency))
            st["last_latency"] = latency
            st["last_up"]      = success
            if latency > st["max_ms"]:
                st["max_ms"] = latency
            pct = (st["success"] / st["total"]) * 100

            si = self.table.item(row, COL_STATUS)
            if si:
                si.setText("UP" if success else "DOWN")
                si.setForeground(QColor(GREEN if success else RED))

            li = self.table.item(row, COL_LATENCY)
            if li:
                li.setText(f"{latency:.1f} ms" if success else "—")
                if success:
                    li.setForeground(QColor(
                        GREEN if latency < 50 else YELLOW if latency < 150 else RED
                    ))

            pi = self.table.item(row, COL_PCT)
            if pi:
                pi.setText(f"{pct:.1f}%")
                pi.setForeground(QColor(
                    GREEN if pct >= 90 else YELLOW if pct >= 70 else RED
                ))

            ci = self.table.item(row, COL_COUNT)
            if ci:
                ci.setText(str(st["total"]))

            spark = self._sparks.get(host)
            if spark:
                spark.update_history(st["history"], st["max_ms"])

    # ── Sorting ───────────────────────────────────────────────────────────────

    def _on_header_clicked(self, col: int):
        if col == COL_HISTORY:
            return   # histogram follows, not sortable directly
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = True
        self._repopulate_table()

    def _repopulate_table(self):
        col = self._sort_col
        asc = self._sort_asc

        def sort_key(host):
            st = self._stats[host]
            if col == COL_HOST:    return host.lower()
            if col == COL_STATUS:  return 0 if st["last_up"] else 1
            if col == COL_LATENCY: return st["last_latency"]
            if col == COL_PCT:
                t = st["total"]
                return (st["success"] / t) if t else 0.0
            if col == COL_COUNT:   return st["total"]
            return host.lower()

        hosts = sorted(self._stats.keys(), key=sort_key, reverse=not asc)

        # Rebuild table without clearing stats
        self.table.setRowCount(0)
        self._sparks.clear()

        for row, host in enumerate(hosts):
            st = self._stats[host]
            st["row"] = row
            self.table.insertRow(row)

            hi = QTableWidgetItem(host)
            hi.setFont(QFont("Consolas", 10))
            self.table.setItem(row, COL_HOST, hi)

            # Status
            up  = st["last_up"]
            si  = QTableWidgetItem("UP" if up else ("DOWN" if up is False else "—"))
            if up is not None:
                si.setForeground(QColor(GREEN if up else RED))
            self.table.setItem(row, COL_STATUS, si)

            # Latency
            lat = st["last_latency"]
            li  = QTableWidgetItem(f"{lat:.1f} ms" if (up and lat) else "—")
            if up and lat:
                li.setForeground(QColor(
                    GREEN if lat < 50 else YELLOW if lat < 150 else RED
                ))
            self.table.setItem(row, COL_LATENCY, li)

            # Success %
            total   = st["total"]
            success = st["success"]
            pct     = (success / total * 100) if total else 0.0
            pi      = QTableWidgetItem(f"{pct:.1f}%" if total else "—")
            if total:
                pi.setForeground(QColor(
                    GREEN if pct >= 90 else YELLOW if pct >= 70 else RED
                ))
            self.table.setItem(row, COL_PCT, pi)

            # Ping count
            ci = QTableWidgetItem(str(total) if total else "—")
            self.table.setItem(row, COL_COUNT, ci)

            # Sparkline
            spark = SparkLabel()
            spark.update_history(st["history"], st["max_ms"])
            self.table.setRowHeight(row, 22)
            self.table.setCellWidget(row, COL_HISTORY, spark)
            self._sparks[host] = spark

        # Update header labels with sort indicator
        base_labels = ["Host", "Status", "Latency", "Success %", "Pings", "History (last 30)"]
        for c, lbl in enumerate(base_labels):
            if c == self._sort_col:
                indicator = " ▲" if asc else " ▼"
                self.table.horizontalHeaderItem(c).setText(lbl + indicator)
            else:
                self.table.horizontalHeaderItem(c).setText(lbl)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _set_status(self, msg: str):
        self._status_lbl.setText(f"[{datetime.now().strftime('%H:%M:%S')}]  {msg}")

    def closeEvent(self, event):
        self._on_stop()
        event.accept()


# ─── Entry Point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    pal = app.palette()
    pal.setColor(QPalette.Window,          QColor(DARK_BG))
    pal.setColor(QPalette.WindowText,      QColor(TEXT_FG))
    pal.setColor(QPalette.Base,            QColor(PANEL_BG))
    pal.setColor(QPalette.AlternateBase,   QColor(DARK_BG))
    pal.setColor(QPalette.Text,            QColor(TEXT_FG))
    pal.setColor(QPalette.Button,          QColor(BORDER))
    pal.setColor(QPalette.ButtonText,      QColor(TEXT_FG))
    pal.setColor(QPalette.Highlight,       QColor(ACCENT))
    pal.setColor(QPalette.HighlightedText, QColor(DARK_BG))
    app.setPalette(pal)
    win = PingMonitor()
    win.show()
    sys.exit(app.exec_())