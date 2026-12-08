import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)

WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowDisplayAffinity.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def is_cloaked(hwnd):
    value = wintypes.DWORD(0)
    result = dwmapi.DwmGetWindowAttribute(
        hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)
    )
    return result == 0 and value.value != 0


def process_name(pid):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return "?"
    try:
        size = wintypes.DWORD(512)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value.rsplit("\\", 1)[-1]
        return "?"
    finally:
        kernel32.CloseHandle(handle)


def window_title(hwnd):
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def is_excluded(hwnd):
    affinity = wintypes.DWORD(0)
    if user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity)):
        return affinity.value == WDA_EXCLUDEFROMCAPTURE
    return False


def set_excluded(hwnd, excluded):
    flag = WDA_EXCLUDEFROMCAPTURE if excluded else WDA_NONE
    if user32.SetWindowDisplayAffinity(hwnd, flag):
        return True, ""
    code = ctypes.get_last_error()
    if code == 5:
        return False, "Zugriff verweigert (Fenster laeuft erhoeht?)"
    return False, f"WinAPI-Fehler {code}"


def enumerate_windows():
    windows = []

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        if is_cloaked(hwnd):
            return True
        title = window_title(hwnd)
        if not title:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        windows.append((hwnd, title, process_name(pid.value)))
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return sorted(windows, key=lambda item: (item[2].lower(), item[1].lower()))


class CaptureShield(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Capture Shield")
        self.resize(760, 520)
        self.tracked = set()

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Fenster", "Prozess", "Status"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)

        self.status = QLabel("Bereit")
        self.status.setWordWrap(True)

        hide_button = QPushButton("Aus Capture ausschliessen")
        show_button = QPushButton("Wieder sichtbar machen")
        refresh_button = QPushButton("Aktualisieren")

        hide_button.clicked.connect(lambda: self.apply_to_selection(True))
        show_button.clicked.connect(lambda: self.apply_to_selection(False))
        refresh_button.clicked.connect(self.refresh)

        buttons = QHBoxLayout()
        buttons.addWidget(hide_button)
        buttons.addWidget(show_button)
        buttons.addStretch()
        buttons.addWidget(refresh_button)

        layout = QVBoxLayout()
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(self.status)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)

        self.refresh()

        self.keeper = QTimer(self)
        self.keeper.setInterval(2000)
        self.keeper.timeout.connect(self.reapply_tracked)
        self.keeper.start()

    def refresh(self):
        selected = {self.hwnd_at(row) for row in self.selected_rows()}
        self.table.setRowCount(0)
        for hwnd, title, process in enumerate_windows():
            row = self.table.rowCount()
            self.table.insertRow(row)
            title_item = QTableWidgetItem(title)
            title_item.setData(Qt.UserRole, int(hwnd))
            self.table.setItem(row, 0, title_item)
            self.table.setItem(row, 1, QTableWidgetItem(process))
            state = "geschuetzt" if is_excluded(hwnd) else "sichtbar"
            self.table.setItem(row, 2, QTableWidgetItem(state))
            if int(hwnd) in selected:
                self.table.selectRow(row)

    def selected_rows(self):
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def hwnd_at(self, row):
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def apply_to_selection(self, excluded):
        rows = self.selected_rows()
        if not rows:
            self.status.setText("Kein Fenster ausgewaehlt.")
            return
        failures = []
        for row in rows:
            hwnd = self.hwnd_at(row)
            if hwnd is None:
                continue
            ok, message = set_excluded(hwnd, excluded)
            if ok:
                if excluded:
                    self.tracked.add(hwnd)
                else:
                    self.tracked.discard(hwnd)
            else:
                failures.append(f"{self.table.item(row, 0).text()}: {message}")
        self.refresh()
        if failures:
            self.status.setText(" | ".join(failures))
        else:
            action = "ausgeschlossen" if excluded else "freigegeben"
            self.status.setText(f"{len(rows)} Fenster {action}.")

    def reapply_tracked(self):
        for hwnd in list(self.tracked):
            if not user32.IsWindow(hwnd):
                self.tracked.discard(hwnd)
                continue
            if not is_excluded(hwnd):
                set_excluded(hwnd, True)


def main():
    if sys.platform != "win32":
        print("Dieses Tool laeuft nur unter Windows.")
        return 1
    app = QApplication(sys.argv)
    window = CaptureShield()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
