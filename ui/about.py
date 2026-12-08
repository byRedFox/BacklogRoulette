"""Страница «О программе».

Часть пакета ui (раньше — один файл MySteamRandomApp.py)."""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CaptionLabel, FluentIcon as FIF, PushButton, SubtitleLabel, TitleLabel
import core

from ._base import APP_NAME, AUTHOR, AUTHOR_NICK, COPYRIGHT, LICENSE_NAME, REPO_URL, __version__

# --- Страница «О программе» -------------------------------------------------
class AboutPage(QWidget):
    """Значок, название с версией, автор, лицензия и ссылки на проект."""

    def __init__(self, window):
        super().__init__()
        self.setObjectName("aboutPage")
        self.win = window

        icon = QLabel(self)
        icon_path = core.find_resource(core.ICON_NAME)
        if icon_path:
            icon.setPixmap(QIcon(icon_path).pixmap(96, 96))
        icon.setFixedSize(96, 96)

        name = SubtitleLabel(f"{APP_NAME} {__version__}", self)
        about = BodyLabel("Рандомайзер «Во что поиграть дальше?» для библиотеки Steam: крутите барабан "
                          "с обложками — он сам выберет, во что играть.", self)
        about.setWordWrap(True)
        author = BodyLabel(f"Автор: {AUTHOR} ({AUTHOR_NICK})", self)
        rights = CaptionLabel(f"{COPYRIGHT}. Свободная программа, распространяется по лицензии "
                              f"{LICENSE_NAME}. Steam — торговая марка Valve Corporation; "
                              f"программа не связана с Valve.", self)
        rights.setWordWrap(True)

        github = PushButton("Страница проекта", self, FIF.GITHUB)
        github.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL)))
        issues = PushButton("Сообщить об ошибке", self, FIF.FEEDBACK)
        issues.setToolTip("Откроется GitHub. Приложите логи: вкладка «Логи» → «Копировать всё»")
        issues.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL + "/issues")))
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(github)
        buttons.addWidget(issues)
        buttons.addStretch(1)

        text = QVBoxLayout()
        text.setSpacing(4)
        for widget in (name, about, author, rights):
            text.addWidget(widget)
        text.addSpacing(6)
        text.addLayout(buttons)
        card = QHBoxLayout()
        card.setSpacing(20)
        card.addWidget(icon, 0, Qt.AlignTop)
        card.addLayout(text, 1)
        card_box = QWidget(self)
        card_box.setLayout(card)
        card_box.setMaximumWidth(760)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(36, 20, 36, 28)
        layout.setSpacing(12)
        layout.addWidget(TitleLabel("О программе", self))
        layout.addSpacing(8)
        layout.addWidget(card_box)
        layout.addStretch(1)
